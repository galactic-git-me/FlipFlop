function Start-DevelopmentServerTask {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$RuntimePath,
        [Parameter(Mandatory = $true)][string]$RepositoryRoot,
        [Parameter(Mandatory = $true)][string]$StorefrontRepository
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

    $arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{0}" -RepositoryRoot "{1}" -StorefrontRepository "{2}"' -f `
        $taskScript, $repositoryRoot, $storefrontRepository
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
        if ($actualAction.Execute -cne $powerShell -or $actualAction.Arguments -cne $arguments -or
            $actualAction.WorkingDirectory -cne $runtimePath -or $actualUserSid -cne $expectedUserSid -or
            [string]$existing.Principal.LogonType -cne 'Interactive' -or
            [string]$existing.Principal.RunLevel -cne 'Limited') {
            throw "Scheduled task '$taskName' exists with a different action or user; refusing to overwrite it."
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
