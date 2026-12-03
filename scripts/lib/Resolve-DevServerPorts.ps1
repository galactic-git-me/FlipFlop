function Resolve-DevServerPorts {
    $reserved = @(4311, 18000, 11433, 11434, 11435, 11436)

    function Read-Port([string]$Name, [int]$DefaultValue) {
        $raw = [Environment]::GetEnvironmentVariable($Name, 'Process')
        if ([string]::IsNullOrWhiteSpace($raw)) { return $DefaultValue }
        $value = 0
        if (-not [int]::TryParse($raw, [ref]$value) -or $value -lt 1024 -or $value -gt 65535) {
            throw "$Name must be an integer TCP port between 1024 and 65535."
        }
        return $value
    }

    $admin = Read-Port 'FLIPFLOP_DEV_ADMIN_PORT' 4312
    $storefront = Read-Port 'FLIPFLOP_DEV_STOREFRONT_PORT' 4313
    if ($admin -eq $storefront) { throw 'DEV admin and storefront ports must be different.' }
    foreach ($port in @($admin, $storefront)) {
        if ($port -in $reserved) { throw "DEV web port $port conflicts with a reserved FlipFlop service port." }
    }
    return [pscustomobject]@{ Admin = $admin; Storefront = $storefront }
}
