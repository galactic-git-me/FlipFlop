# FlipFlop local development launcher (Windows)
# Starts only development services. Production runs on andromeda-ts.

param(
    [switch]$NoBackend,
    [switch]$NoAdmin,
    [switch]$NoFrontend,
    [switch]$GemRadarStandalone,
    [switch]$NoGemRadarStandalone,
    [switch]$NoOllamaGateway,
    [switch]$BuildExtension,
    [switch]$AllowDetachedDev,
    [switch]$LocalAdminSignIn,
    [switch]$CheckOnly,
    [switch]$StopOnly
)

# Run Gem Radar's submission queue in its dedicated process by default. The
# legacy opt-in switch remains supported, and the new opt-out is explicit.
$useGemRadarStandalone = $GemRadarStandalone -or (-not $NoGemRadarStandalone -and -not $NoBackend)

$ErrorActionPreference = 'Stop'
if ($LocalAdminSignIn -and ($NoBackend -or $NoAdmin)) {
    throw 'Local admin sign-in requires starting the backend and admin together.'
}
. (Join-Path $PSScriptRoot 'lib\Resolve-DevStorefrontPath.ps1')
. (Join-Path $PSScriptRoot 'lib\Resolve-DevServerPorts.ps1')
. (Join-Path $PSScriptRoot 'lib\Resolve-ManagedDevelopmentRepositoryRoots.ps1')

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

$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$storefrontRoot = Resolve-DevStorefrontPath -RepositoryRoot $projectRoot
$developmentPorts = Resolve-DevServerPorts
$adminPort = $developmentPorts.Admin
$storefrontPort = $developmentPorts.Storefront
$logsDir = Join-Path $projectRoot 'logs'
$apiRoot = Join-Path $projectRoot 'flipflop-api'
$launcherRunId = "$(Get-Date -Format 'yyyyMMdd-HHmmss')-$PID"
$configuredRepositoryRoots = @([Environment]::GetEnvironmentVariable('FLIPFLOP_WORKTREE_REPO'))
$additionalRepositoryRoots = [Environment]::GetEnvironmentVariable('FLIPFLOP_ADDITIONAL_REPOSITORY_ROOTS')
if (-not [string]::IsNullOrWhiteSpace($additionalRepositoryRoots)) {
    $configuredRepositoryRoots += $additionalRepositoryRoots -split ';'
}
$managedRepositoryRoots = Resolve-ManagedDevelopmentRepositoryRoots `
    -ProjectRoot $projectRoot -ConfiguredRoots $configuredRepositoryRoots

function Get-ApiEnvironmentValue([string]$Name) {
    if ($Name -eq 'OLLAMA_BASE_URL') {
        $devProcessValue = [Environment]::GetEnvironmentVariable('DEV_OLLAMA_BASE_URL')
        if (-not [string]::IsNullOrWhiteSpace($devProcessValue)) { return $devProcessValue.Trim() }
    } else {
        $processValue = [Environment]::GetEnvironmentVariable($Name)
        if (-not [string]::IsNullOrWhiteSpace($processValue)) { return $processValue.Trim() }
    }

    foreach ($fileName in @('.env.local', '.env')) {
        $filePath = Join-Path $apiRoot $fileName
        if (-not (Test-Path -LiteralPath $filePath)) { continue }
        foreach ($line in Get-Content -LiteralPath $filePath) {
            if ($line -match "^\s*$([regex]::Escape($Name))\s*=\s*(.*?)\s*$") {
                $value = $Matches[1].Trim().Trim('"').Trim("'")
                if (-not [string]::IsNullOrWhiteSpace($value)) { return $value }
            }
        }
    }
    if ($Name -eq 'OLLAMA_BASE_URL') {
        $processValue = [Environment]::GetEnvironmentVariable($Name)
        if (-not [string]::IsNullOrWhiteSpace($processValue)) { return $processValue.Trim() }
        return 'http://127.0.0.1:11435'
    }
    if ($Name -eq 'OLLAMA_MODEL') { return 'qwen2.5:7b-instruct' }
    throw "$Name must be set in the process environment or flipflop-api/.env.local/.env."
}

function Get-ApiLocalEnvironmentValue([string]$Name) {
    $filePath = Join-Path $apiRoot '.env.local'
    if (-not (Test-Path -LiteralPath $filePath)) {
        throw "Development-only $Name must be set in flipflop-api/.env.local."
    }
    foreach ($line in Get-Content -LiteralPath $filePath) {
        if ($line -match "^\s*$([regex]::Escape($Name))\s*=\s*(.*?)\s*$") {
            $value = $Matches[1].Trim().Trim('"').Trim("'")
            if (-not [string]::IsNullOrWhiteSpace($value)) { return $value }
        }
    }
    throw "Development-only $Name must be set in flipflop-api/.env.local; refusing to fall back to .env."
}

function Assert-DevelopmentPrerequisites {
    $required = @()
    if (-not $NoBackend) { $required += Join-Path $projectRoot 'flipflop-api\.venv\Scripts\python.exe' }
    if (-not $NoAdmin) { $required += Join-Path $projectRoot 'flipflop-admin\package.json' }
    if (-not $NoFrontend) { $required += Join-Path $storefrontRoot 'package.json' }
    foreach ($path in $required) {
        if (-not (Test-Path -LiteralPath $path)) { throw "Development prerequisite is missing: $path" }
    }
    if ((-not $NoAdmin -or -not $NoFrontend) -and -not (Get-Command npm.cmd -ErrorAction SilentlyContinue)) {
        throw 'npm.cmd is not available on PATH.'
    }

}

function Stop-PortListener([int]$Port) {
    $listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    foreach ($ownerPid in @($listeners | Select-Object -ExpandProperty OwningProcess -Unique)) {
        if ($ownerPid -and $ownerPid -ne 0) {
            & taskkill.exe /PID $ownerPid /T /F 2>&1 | Out-Null
            Write-Host "  [OK] Freed development port $Port" -ForegroundColor Green
        }
    }
}

function Stop-FlipFlopProcessTree([int]$ProcessId) {
    if (-not $ProcessId -or $ProcessId -eq $PID) { return }
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$ProcessId" -ErrorAction SilentlyContinue
    if (-not $process) { return }
    $listenerCommandLine = [string]$process.CommandLine
    $hasRepositoryContext = $false
    $hasFlipFlopServerCommand = $false
    $hasManagedLauncherCommand = $false
    $ancestor = $process
    # Next.js can move the listener into start-server.js with a node_modules-link path;
    # validate its parent chain so a DEV child is recognized without trusting its path alone.
    for ($depth = 0; $ancestor -and $depth -lt 12; $depth++) {
        $commandLine = [string]$ancestor.CommandLine
        if (@($managedRepositoryRoots | Where-Object { $commandLine -match [regex]::Escape($_) }).Count -gt 0) { $hasRepositoryContext = $true }
        if ($commandLine -match 'run_dev\.py|next dev|next-server|start-server\.js|uvicorn') { $hasFlipFlopServerCommand = $true }
        if ($ancestor.Name -eq 'cmd.exe' -and
            $commandLine -match [regex]::Escape($logsDir) -and
            $commandLine -match '(backend|gemradar-api|admin|frontend)-\d{8}-\d{6}-\d+\.log') {
            $hasManagedLauncherCommand = $true
        }
        if ($hasRepositoryContext -and ($hasFlipFlopServerCommand -or $hasManagedLauncherCommand)) { break }

        $parentId = [int]$ancestor.ParentProcessId
        if (-not $parentId -or $parentId -eq $ancestor.ProcessId) { break }
        $ancestor = Get-CimInstance Win32_Process -Filter "ProcessId=$parentId" -ErrorAction SilentlyContinue
    }
    $owned = $hasRepositoryContext -and ($hasFlipFlopServerCommand -or $hasManagedLauncherCommand)
    if (-not $owned) { throw "Refusing to stop unrelated PID $ProcessId ($listenerCommandLine) on a DEV port." }
    & taskkill.exe /PID $ProcessId /T /F 2>&1 | Out-Null
}

function Stop-DevelopmentProcesses([int[]]$Ports) {
    foreach ($port in $Ports) {
        $listeners = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
        foreach ($ownerPid in @($listeners | Select-Object -ExpandProperty OwningProcess -Unique)) {
            if ($ownerPid -and $ownerPid -ne 0) {
                Stop-FlipFlopProcessTree -ProcessId $ownerPid
                Write-Host "  [OK] Stopped FlipFlop process tree on DEV port $port" -ForegroundColor Green
            }
        }
    }
    # Killing only the listening reloader worker leaves its supervisor alive.
    # Its launcher command includes this checkout's per-run log path.
    if ($Ports -contains 4311) {
        Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -match 'run_dev\.py' -and $_.CommandLine -match '--port\s+4311' } |
            ForEach-Object {
                $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$($_.ParentProcessId)" -ErrorAction SilentlyContinue
                $parentHasRepositoryContext = $parent -and @($managedRepositoryRoots | Where-Object { $parent.CommandLine -match [regex]::Escape($_) }).Count -gt 0
                if ($parentHasRepositoryContext -and $parent.CommandLine -match 'run_dev\.py') {
                    Stop-FlipFlopProcessTree -ProcessId $parent.ProcessId
                }
            }
    }
}

function Test-ListeningPort([int]$Port) {
    # Get-NetTCPConnection can briefly miss active listeners during rapid
    # Next.js reloads. Confirm readiness by opening a short loopback TCP socket.
    $client = [System.Net.Sockets.TcpClient]::new()
    $waitHandle = $null
    try {
        $connect = $client.BeginConnect([System.Net.IPAddress]::Loopback, $Port, $null, $null)
        $waitHandle = $connect.AsyncWaitHandle
        if (-not $waitHandle.WaitOne(500)) { return $false }
        $client.EndConnect($connect)
        return $client.Connected
    } catch {
        return $false
    } finally {
        if ($waitHandle) { $waitHandle.Dispose() }
        $client.Dispose()
    }
}

function Test-OllamaEngineAcceptsWork {
    # /api/version keeps answering when Ollama's scheduler is wedged and every
    # generation is refused with 503 "maximum pending requests exceeded". Only
    # that refusal counts as unhealthy; a slow or busy engine is left alone.
    $payload = @{
        model = (Get-ApiEnvironmentValue 'OLLAMA_MODEL')
        messages = @(@{ role = 'user'; content = 'Reply OK.' })
        stream = $false
        keep_alive = -1
        options = @{ num_predict = 1 }
    } | ConvertTo-Json -Depth 5 -Compress
    try {
        Invoke-RestMethod -Uri 'http://127.0.0.1:11433/api/chat' -Method Post `
            -ContentType 'application/json' -Body $payload -TimeoutSec 120 | Out-Null
        return $true
    } catch {
        $response = $_.Exception.Response
        return -not ($null -ne $response -and [int]$response.StatusCode -eq 503)
    }
}

function Get-OllamaServiceFailures {
    $failures = @()
    try {
        $engine = Invoke-RestMethod -Uri 'http://127.0.0.1:11433/api/version' -TimeoutSec 2
        if ([string]::IsNullOrWhiteSpace([string]$engine.version)) { $failures += 'engine:11433' }
        elseif (-not (Test-OllamaEngineAcceptsWork)) { $failures += 'engine-queue:11433' }
    } catch {
        $failures += 'engine:11433'
    }

    foreach ($gateway in @(
        @{ Port = 11434; Priority = 'other' },
        @{ Port = 11435; Priority = 'dev' },
        @{ Port = 11436; Priority = 'production' }
    )) {
        try {
            $health = Invoke-RestMethod -Uri "http://127.0.0.1:$($gateway.Port)/health" -TimeoutSec 2
            if ($health.status -ne 'ok' -or
                $health.priority -ne $gateway.Priority -or
                $health.generation_concurrency -ne 4 -or
                $health.ollama_num_parallel -ne 4 -or
                $health.gpu_only -ne $true) {
                $failures += "gateway:$($gateway.Port)"
            }
        } catch {
            $failures += "gateway:$($gateway.Port)"
        }
    }
    return $failures
}

function Get-PriorityGatewayInstanceCount([object[]]$Processes) {
    # The supervisor and gateway child share the same command line; count the
    # root process once, along with any additional independent gateway roots.
    $gatewayIds = @($Processes | ForEach-Object { $_.ProcessId })
    return @($Processes | Where-Object { $_.ParentProcessId -notin $gatewayIds }).Count
}

function Ensure-OllamaPriorityGateway {
    if ($NoOllamaGateway) {
        Write-Host '[SKIP] Ollama priority gateway check disabled.' -ForegroundColor Yellow
        return
    }

    $failures = @(Get-OllamaServiceFailures)
    $gatewayProcesses = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        $_.CommandLine -match '(?i)ollama-priority-gateway[\\/]server\.py'
    })
    $gatewayInstances = Get-PriorityGatewayInstanceCount $gatewayProcesses
    $duplicateOrMissingGateway = $gatewayInstances -ne 1
    $needsRestart = $failures.Count -gt 0 -or $duplicateOrMissingGateway
    if ($needsRestart) {
        $reason = if ($duplicateOrMissingGateway) { "gateway service instances: $gatewayInstances" } else { "unhealthy services: $($failures -join ', ')" }
        Write-Host "[*] Starting/reconfiguring Ollama for four concurrent requests ($reason)..." -ForegroundColor Cyan
        & (Join-Path $projectRoot 'services\ollama-priority-gateway\start-prometheus-services.ps1') -ForceRestart
    }

    $deadline = [DateTime]::UtcNow.AddSeconds(20)
    do {
        $failures = @(Get-OllamaServiceFailures)
        if ($failures.Count -eq 0) { break }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $deadline)

    if ($failures.Count -gt 0) {
        throw "Ollama priority services did not become healthy. Check: $($failures -join ', ')"
    }
    Write-Host '[OK] Ollama: engine 11433; DEV gateway and Ollama each allow four concurrent generations.' -ForegroundColor Green
}

function Warm-OllamaModel([string]$BaseUrl, [string]$Model) {
    if ($NoOllamaGateway) { return }

    $uri = "$($BaseUrl.TrimEnd('/'))/api/chat"
    $payload = @{
        model = $Model
        messages = @(@{ role = 'user'; content = 'Reply OK.' })
        stream = $false
        keep_alive = -1
        options = @{ num_predict = 1 }
    } | ConvertTo-Json -Depth 5 -Compress

    Write-Host "[*] Loading Ollama model '$Model' and keeping it resident..." -ForegroundColor Cyan
    try {
        Invoke-RestMethod -Uri $uri -Method Post -ContentType 'application/json' `
            -Body $payload -TimeoutSec 180 | Out-Null
        Write-Host "[OK] Ollama model '$Model' is loaded and will stay resident until Ollama stops." -ForegroundColor Green
    } catch {
        Write-Host "[WARN] Could not warm Ollama model '$Model': $($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host '[WARN] The API can still use its configured cloud fallback; check the model name and Ollama logs.' -ForegroundColor Yellow
    }
}

function Start-DevelopmentServer {
    param(
        [string]$Name,
        [string]$WorkingDirectory,
        [string]$Command,
        [int]$Port,
        [ConsoleColor]$Color,
        [string]$LocalAdminKey
    )

    # Each launcher run gets independent files. An abandoned DEV child can
    # keep its redirected log open after its listening port has gone away.
    $logFile = Join-Path $logsDir "$Name-$launcherRunId.log"
    $arguments = @('/d', '/s', '/c', "$Command > `"$logFile`" 2>&1")
    $previousKey = $env:FLIPFLOP_LOCAL_ADMIN_KEY
    try {
        $env:FLIPFLOP_LOCAL_ADMIN_KEY = $LocalAdminKey
        $process = Start-Process -FilePath 'cmd.exe' -ArgumentList $arguments -WorkingDirectory $WorkingDirectory -NoNewWindow -PassThru
    } finally {
        $env:FLIPFLOP_LOCAL_ADMIN_KEY = $previousKey
    }
    return @{ Name = $Name; Process = $process; Port = $Port; Color = $Color; LogFile = $logFile }
}

if (-not $StopOnly) { Assert-DevelopmentPrerequisites }
$sourceBranch = (@(& git -C $projectRoot branch --show-current 2>$null) -join '').Trim()
$sourceBranch = if ([string]::IsNullOrWhiteSpace($sourceBranch) -and $AllowDetachedDev) { 'main' } else { $sourceBranch }
$sourceCommit = (@(& git -C $projectRoot rev-parse HEAD 2>$null) -join '').Trim()
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($sourceCommit)) {
    throw 'Could not determine the validated source commit for this DEV checkout.'
}
$sourceChanges = @(& git -C $projectRoot status --porcelain -- . 2>$null)
if ($LASTEXITCODE -ne 0) { throw 'Could not determine whether the DEV source checkout has local changes.' }
$sourceDirty = if ($sourceChanges.Count -gt 0) { 'true' } else { 'false' }
$env:FLIPFLOP_SOURCE_COMMIT = $sourceCommit
$env:FLIPFLOP_SOURCE_BRANCH = $sourceBranch
$env:FLIPFLOP_SOURCE_DIRTY = $sourceDirty
$env:NEXT_PUBLIC_SOURCE_COMMIT = $sourceCommit
$env:NEXT_PUBLIC_SOURCE_BRANCH = $sourceBranch
$env:NEXT_PUBLIC_SOURCE_DIRTY = $sourceDirty

if ($CheckOnly) {
    Write-Host '[OK] Development launcher syntax and prerequisites are valid.' -ForegroundColor Green
    exit 0
}

if ($StopOnly) {
    $portsToStop = @($adminPort, $storefrontPort, 4311)
    if ($useGemRadarStandalone) { $portsToStop += 18000 }
    Write-Host '[*] Stopping only FlipFlop-owned DEV processes before runtime-state migration...' -ForegroundColor Cyan
    Stop-DevelopmentProcesses -Ports $portsToStop
    Write-Host '[OK] FlipFlop DEV processes are stopped.' -ForegroundColor Green
    exit 0
}

Write-Host ''
Write-Host '============================================================' -ForegroundColor Cyan
Write-Host '              FLIPFLOP DEVELOPMENT SERVERS' -ForegroundColor Cyan
Write-Host '============================================================' -ForegroundColor Cyan
Write-Host 'Environment: DEV on prometheus-ts (hot reload enabled)' -ForegroundColor Yellow
Write-Host 'Production:  untouched on andromeda-ts' -ForegroundColor Gray
Write-Host ''

if ($BuildExtension) {
    & (Join-Path $PSScriptRoot 'prepare-extension.ps1') -Mode development -ProjectRoot $projectRoot
}

if ($useGemRadarStandalone) {
    Write-Host '[*] Gem Radar queue processing will run in the standalone worker process.' -ForegroundColor Cyan
} else {
    Write-Host '[*] Gem Radar queue processing will run inside the main API process.' -ForegroundColor Yellow
}

Ensure-OllamaPriorityGateway
New-Item -ItemType Directory -Path $logsDir -Force | Out-Null

$portsToClean = @()
if (-not $NoBackend) { $portsToClean += 4311 }
if (-not $NoAdmin) { $portsToClean += $adminPort }
if (-not $NoFrontend) { $portsToClean += $storefrontPort }
if ($useGemRadarStandalone) { $portsToClean += 18000 }

Write-Host '[*] Clearing selected development ports...' -ForegroundColor Cyan
Stop-DevelopmentProcesses -Ports $portsToClean

$env:FLIPFLOP_RUNTIME_ENV = 'development'
$env:EBAY_ENVIRONMENT = 'production'
$env:EBAY_LISTING_ENVIRONMENT = 'sandbox'
$amazonSpApiEnvironment = Get-ApiLocalEnvironmentValue 'AMAZON_SP_API_ENVIRONMENT'
if ($amazonSpApiEnvironment -notin @('production', 'sandbox')) {
    throw 'AMAZON_SP_API_ENVIRONMENT in flipflop-api/.env.local must be production or sandbox.'
}
$env:AMAZON_SP_API_ENVIRONMENT = $amazonSpApiEnvironment
$env:AMAZON_SP_API_SELLER_ID = Get-ApiLocalEnvironmentValue 'AMAZON_SP_API_SELLER_ID'
Remove-Item Env:AMAZON_SP_API_ENDPOINT -ErrorAction SilentlyContinue
if ($amazonSpApiEnvironment -eq 'production') {
    $env:AMAZON_SP_API_ENDPOINT = Get-ApiEnvironmentValue 'AMAZON_SP_API_ENDPOINT'
} else {
    Remove-Item Env:AMAZON_SP_API_SANDBOX_ENDPOINT -ErrorAction SilentlyContinue
}
if (-not $NoBackend) {
    foreach ($name in @(
        'AMAZON_SP_API_CLIENT_ID',
        'AMAZON_SP_API_CLIENT_SECRET',
        'AMAZON_SP_API_REFRESH_TOKEN',
        'AMAZON_SP_API_MARKETPLACE_ID'
    )) {
        [Environment]::SetEnvironmentVariable($name, (Get-ApiLocalEnvironmentValue $name), 'Process')
    }
}
$ollamaBaseUrl = Get-ApiEnvironmentValue 'OLLAMA_BASE_URL'
$ollamaModel = Get-ApiEnvironmentValue 'OLLAMA_MODEL'
$env:OLLAMA_BASE_URL = $ollamaBaseUrl
$env:OLLAMA_MODEL = $ollamaModel
Warm-OllamaModel -BaseUrl $ollamaBaseUrl -Model $ollamaModel

$sourceState = if ($sourceDirty -eq 'true') { 'dirty local DEV source' } else { 'clean DEV source' }
Write-Host "[*] Starting source $($env:FLIPFLOP_SOURCE_BRANCH)@$sourceCommit ($sourceState)" -ForegroundColor Cyan

$servers = @()
$apiUrl = 'http://127.0.0.1:4311'
$adminBind = '0.0.0.0'
$localAdminKey = ''
$localAdminEnvironment = 'set "NEXT_PUBLIC_FLIPFLOP_LOCAL_ADMIN=" && set "FLIPFLOP_LOCAL_ADMIN_ORIGIN=" && '
if ($LocalAdminSignIn) {
    $adminBind = '127.0.0.1'
    $keyBytes = [byte[]]::new(32)
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $random.GetBytes($keyBytes)
        $localAdminKey = [Convert]::ToBase64String($keyBytes)
    } finally {
        $random.Dispose()
    }
    $localAdminEnvironment = "set `"NEXT_PUBLIC_FLIPFLOP_LOCAL_ADMIN=1`" && set `"FLIPFLOP_LOCAL_ADMIN_ORIGIN=http://127.0.0.1:$adminPort`" && "
}

if (-not $NoBackend) {
    $corsOrigins = "http://localhost:$adminPort,http://127.0.0.1:$adminPort,http://localhost:$storefrontPort,http://127.0.0.1:$storefrontPort"
    $externalGemRadarWorkerEnvironment = if ($useGemRadarStandalone) { 'set "EXTERNAL_GEM_RADAR_WORKER_ENABLED=true" && ' } else { '' }
    $command = "set `"FLIPFLOP_RUNTIME_ENV=development`" && set `"DEV_LOOPBACK_ADMIN_AUTH=false`" && " + $externalGemRadarWorkerEnvironment + "set `"OLLAMA_BASE_URL=$ollamaBaseUrl`" && set `"OLLAMA_MODEL=$ollamaModel`" && set `"EBAY_ENVIRONMENT=production`" && set `"EBAY_LISTING_ENVIRONMENT=sandbox`" && set `"ADMIN_FRONTEND_URL=http://localhost:$adminPort`" && set `"FRONTEND_URL=http://localhost:$storefrontPort`" && set `"CORS_ALLOWED_ORIGINS=$corsOrigins`" && .venv\Scripts\python.exe run_dev.py --host 127.0.0.1 --port 4311"
    $servers += Start-DevelopmentServer -Name 'backend' -WorkingDirectory (Join-Path $projectRoot 'flipflop-api') -Command $command -Port 4311 -Color Yellow -LocalAdminKey $localAdminKey
}

if ($useGemRadarStandalone) {
    $command = "set `"FLIPFLOP_RUNTIME_ENV=development`" && set `"OLLAMA_BASE_URL=$ollamaBaseUrl`" && set `"OLLAMA_MODEL=$ollamaModel`" && set `"PYTHONUNBUFFERED=1`" && .venv\Scripts\python.exe -m uvicorn app.gem_radar_standalone:app --host 127.0.0.1 --port 18000"
    $servers += Start-DevelopmentServer -Name 'gemradar-api' -WorkingDirectory (Join-Path $projectRoot 'flipflop-api') -Command $command -Port 18000 -Color Blue
}

if (-not $NoAdmin) {
    $command = $localAdminEnvironment + "set `"NODE_ENV=development`" && set `"NEXT_DIST_DIR=.next-dev`" && set `"PUBLIC_HOST=http://localhost:$adminPort`" && set `"BACKEND_URL=$apiUrl`" && set `"NEXT_PUBLIC_API_URL=$apiUrl`" && set `"NEXT_PUBLIC_FLIPFLOP_ENV=development`" && set `"EBAY_OPS_BACKEND_URL=$apiUrl`" && set `"GEMRADAR_URL=$apiUrl`" && set `"NEXT_PUBLIC_OLLAMA_BASE_URL=$ollamaBaseUrl`" && set `"NEXT_PUBLIC_OLLAMA_MODEL=$ollamaModel`" && npm.cmd run dev -- --webpack -p $adminPort -H $adminBind"
    $servers += Start-DevelopmentServer -Name 'admin' -WorkingDirectory (Join-Path $projectRoot 'flipflop-admin') -Command $command -Port $adminPort -Color Green -LocalAdminKey $localAdminKey
}

if (-not $NoFrontend) {
    $command = "set `"NODE_ENV=development`" && set `"BACKEND_URL=$apiUrl`" && set `"NEXT_PUBLIC_API_URL=$apiUrl`" && set `"NEXT_PUBLIC_FLIPFLOP_ENV=development`" && set `"NEXT_PUBLIC_OLLAMA_BASE_URL=$ollamaBaseUrl`" && set `"NEXT_PUBLIC_OLLAMA_MODEL=$ollamaModel`" && npm.cmd run dev -- --webpack -p $storefrontPort -H 127.0.0.1"
    $servers += Start-DevelopmentServer -Name 'frontend' -WorkingDirectory $storefrontRoot -Command $command -Port $storefrontPort -Color Magenta
}

Write-Host '[*] Waiting for development servers...' -ForegroundColor Cyan
$deadline = [DateTime]::UtcNow.AddSeconds(30)
do {
    $pending = @($servers | Where-Object { -not (Test-ListeningPort $_.Port) })
    if ($pending.Count -eq 0) { break }
    Start-Sleep -Milliseconds 500
} while ([DateTime]::UtcNow -lt $deadline)

Write-Host ''
foreach ($server in $servers) {
    if (Test-ListeningPort $server.Port) {
        Write-Host "[RUNNING] $($server.Name.PadRight(14)) http://127.0.0.1:$($server.Port)" -ForegroundColor $server.Color
    } else {
        Write-Host "[FAILED]  $($server.Name.PadRight(14)) See $($server.LogFile)" -ForegroundColor Red
    }
}
Write-Host "[INFO] DEV uses production marketplace reads, sandbox eBay listing writes, and Ollama gateway $ollamaBaseUrl (second priority: after production, before other apps)." -ForegroundColor Yellow
Write-Host '[INFO] Press Ctrl+C to stop the development servers started here.' -ForegroundColor Gray

$serverFailureCounts = @{}
$serverReportedDown = @{}
foreach ($server in $servers) {
    $serverFailureCounts[$server.Name] = 0
    $serverReportedDown[$server.Name] = $false
}

try {
    while ($true) {
        Start-Sleep -Seconds 5
        foreach ($server in $servers) {
            $isListening = Test-ListeningPort $server.Port

            if ($isListening) {
                $serverFailureCounts[$server.Name] = 0
                if ($serverReportedDown[$server.Name]) {
                    Write-Host "[RUNNING] $($server.Name) is listening again at http://127.0.0.1:$($server.Port)" -ForegroundColor $server.Color
                    $serverReportedDown[$server.Name] = $false
                }
            } else {
                $serverFailureCounts[$server.Name]++
                # Transient reloads and host load can miss one or two loopback
                # probes. Report an outage only after three consecutive misses
                # across monitoring intervals (about 15 seconds).
                if (-not $serverReportedDown[$server.Name] -and $serverFailureCounts[$server.Name] -ge 3) {
                    Write-Host "[WARN] $($server.Name) has not accepted loopback connections for about 15 seconds; see $($server.LogFile)" -ForegroundColor Yellow
                    $serverReportedDown[$server.Name] = $true
                }
            }
        }
    }
} finally {
    Write-Host ''
    Write-Host '[*] Stopping development servers...' -ForegroundColor Yellow
    foreach ($server in $servers) {
        if (-not $server.Process.HasExited) { Stop-FlipFlopProcessTree -ProcessId $server.Process.Id }
    }
    Write-Host '[OK] Development servers stopped. Ollama and its shared gateway remain running.' -ForegroundColor Green
}