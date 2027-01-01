function Start-DevelopmentServerTask {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$RuntimePath,
        [Parameter(Mandatory = $true)][string]$RepositoryRoot,
        [Parameter(Mandatory = $true)][string]$StorefrontRepository,
        [Parameter(Mandatory = $true)][ValidateRange(1024, 65535)][int]$AdminPort,
        [Parameter(Mandatory = $true)][ValidateRange(1024, 65535)][int]$StorefrontPort
    )

    $taskName = 'FlipFlop Development Servers'
    $runtimePath = [System.IO.Path]::GetFullPath($RuntimePath)
    $repositoryRoot = [System.IO.Path]::GetFullPath($RepositoryRoot)
    $storefrontRepository = [System.IO.Path]::GetFullPath($StorefrontRepository)
    $taskScript = Join-Path $runtimePath 'scripts/run-development-server-task.ps1'
    $powerShell = Join-Path $PSHOME 'pwsh.exe'
    foreach ($path in @($runtimePath, $repositoryRoot, $storefrontRepository, $taskScript, $powerShell)) {
        if (-not (Test-Path -LiteralPath $path)) { throw "DEV scheduled task prerequisite is missing: $path" }
    }

    $arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -RepositoryRoot "{1}" -StorefrontRepository "{2}" -AdminPort {3} -StorefrontPort {4}' -f `
        $taskScript, $repositoryRoot, $storefrontRepository, $AdminPort, $StorefrontPort
    $legacyArguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -RepositoryRoot "{1}" -StorefrontRepository "C:\CodexWorktrees\FlipFlopRelease\FlipFlop.shop-dev-branch-runtime"' -f `
        $taskScript, $repositoryRoot
    $legacyArgumentPrefix = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -RepositoryRoot "{1}" -StorefrontRepository ' -f `
        $taskScript, $repositoryRoot
    $action = New-ScheduledTaskAction -Execute $powerShell -Argument $arguments -WorkingDirectory $runtimePath
    $principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) `
        -LogonType Interactive -RunLevel Limited
    $expectedUser = [string]$principal.UserId
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $description = 'Runs FlipFlop development services outside GitHub Actions job process trees.'
    $existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($existing) {
        $actualAction = @($existing.Actions)[0]
        $actualUser = [string]$existing.Principal.UserId
        try {
            $actualUserSid = (New-Object System.Security.Principal.NTAccount($actualUser)).Translate(
                [System.Security.Principal.SecurityIdentifier]).Value
        } catch {
            throw "Could not verify the registered account for scheduled task '$taskName'."
        }
        $expectedUserSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        # Correct the one known previous DEV task action only after validating
        # its executable, exact script, repo root and user. Other drift is kept intact.
        # The runner's $PSHOME can be the Windows Store alias folder while the registered task
        # uses the Program Files install of the same pwsh.exe, so compare the file name and that it exists.
        $sameExecutable = ([System.IO.Path]::GetFileName($actualAction.Execute) -ceq 'pwsh.exe') -and
            (Test-Path -LiteralPath $actualAction.Execute -PathType Leaf)
        $sameIdentity = $sameExecutable -and
            $actualAction.WorkingDirectory -ceq $runtimePath -and
            $actualUserSid -ceq $expectedUserSid -and
            [string]$existing.Principal.LogonType -ceq 'Interactive' -and
            [string]$existing.Principal.RunLevel -ceq 'Limited'
        if (-not $sameIdentity) {
            throw "Scheduled task '$taskName' exists with a different action or user; refusing to overwrite it."
        }
        if ($actualAction.Arguments -cne $arguments) {
            $knownLegacyArguments = $actualAction.Arguments -ceq $legacyArguments
            $sameVerifiedTaskCommand = $actualAction.Arguments.StartsWith($legacyArgumentPrefix, [StringComparison]::OrdinalIgnoreCase) -and
                $actualAction.Arguments -notmatch '[\r\n]'
            if (-not ($knownLegacyArguments -or $sameVerifiedTaskCommand)) {
                throw "Scheduled task '$taskName' has unexpected arguments; refusing to overwrite it."
            }
            Set-ScheduledTask -TaskName $taskName -Action $action | Out-Null
            Write-Host "Updated the verified legacy DEV task '$taskName' to pass its storefront ports explicitly."
        }
    } else {
        Register-ScheduledTask -TaskName $taskName -Action $action -Settings $settings -Principal $principal `
            -Description $description | Out-Null
        Write-Host "Registered DEV scheduled task '$taskName' for $expectedUser."
    }

    $task = Get-ScheduledTask -TaskName $taskName
    if ($task.State -eq 'Running') {
        Stop-ScheduledTask -TaskName $taskName
        $deadline = [DateTime]::UtcNow.AddSeconds(30)
        do {
            Start-Sleep -Milliseconds 500
            $task = Get-ScheduledTask -TaskName $taskName
        } while ($task.State -eq 'Running' -and [DateTime]::UtcNow -lt $deadline)
        if ($task.State -eq 'Running') { throw "Existing DEV scheduled task '$taskName' did not stop in time." }
    }
    Start-ScheduledTask -TaskName $taskName
    Write-Host "Started DEV scheduled task '$taskName'."
}
