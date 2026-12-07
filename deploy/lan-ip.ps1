<#
.SYNOPSIS
  Print this PC's primary private IPv4 on the active Wi-Fi/Ethernet adapter, for LAN dev mode
  (deploy/compose.lan.yml). With -Write, also set DEV_LAN_HOST=<ip> in deploy/.env.

.DESCRIPTION
  Considers only physical, connected adapters that have an IPv4 default gateway, skips
  virtual ones (vEthernet / WSL / Hyper-V / Docker, VirtualBox, VMware, VPN and tunnel
  adapters such as Cloudflare WARP, Tailscale, WireGuard), keeps RFC 1918 addresses only
  (10/8, 172.16/12, 192.168/16) and picks the one whose default route has the lowest metric.

  -Write edits only the DEV_LAN_HOST line of deploy/.env (replaced if present, appended
  otherwise); every other line is kept as is.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File deploy\lan-ip.ps1
  powershell -ExecutionPolicy Bypass -File deploy\lan-ip.ps1 -Write
#>
[CmdletBinding()]
param(
    [switch]$Write,
    [string]$EnvFile
)
$ErrorActionPreference = 'Stop'
# $PSScriptRoot is not available in param defaults on Windows PowerShell 5.1.
if (-not $EnvFile) { $EnvFile = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) '.env' }

$virtualPattern = 'vEthernet|WSL|Hyper-V|Docker|VirtualBox|VMware|Virtual|VPN|TAP-|TUN|WireGuard|Tailscale|ZeroTier|WARP|Cloudflare|Hamachi|OpenVPN|Fortinet|AnyConnect|Loopback|Bluetooth|Npcap'

function Test-PrivateIPv4([string]$ip) {
    $o = $ip.Split('.') | ForEach-Object { [int]$_ }
    return ($o[0] -eq 10) -or
           ($o[0] -eq 172 -and $o[1] -ge 16 -and $o[1] -le 31) -or
           ($o[0] -eq 192 -and $o[1] -eq 168)
}

$adapters = @(Get-NetAdapter -Physical | Where-Object {
    $_.Status -eq 'Up' -and
    $_.Name -notmatch $virtualPattern -and
    $_.InterfaceDescription -notmatch $virtualPattern
})

$candidates = foreach ($a in $adapters) {
    $route = Get-NetRoute -InterfaceIndex $a.ifIndex -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue |
        Sort-Object RouteMetric | Select-Object -First 1
    if (-not $route) { continue }
    $ifMetric = (Get-NetIPInterface -InterfaceIndex $a.ifIndex -AddressFamily IPv4).InterfaceMetric
    Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.AddressState -eq 'Preferred' -and (Test-PrivateIPv4 $_.IPAddress) } |
        ForEach-Object {
            [pscustomobject]@{
                IP      = $_.IPAddress
                Adapter = $a.Name
                Metric  = $route.RouteMetric + $ifMetric
            }
        }
}

$best = $candidates | Sort-Object Metric | Select-Object -First 1
if (-not $best) {
    Write-Error 'No private IPv4 found on a connected physical Wi-Fi/Ethernet adapter. Is the PC on Wi-Fi/LAN?'
    exit 1
}

foreach ($c in ($candidates | Sort-Object Metric)) {
    Write-Verbose ("candidate {0} on '{1}' (metric {2})" -f $c.IP, $c.Adapter, $c.Metric)
}
[Console]::Error.WriteLine("Using adapter '$($best.Adapter)'")
Write-Output $best.IP

if ($Write) {
    $line = "DEV_LAN_HOST=$($best.IP)"
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    if (Test-Path -LiteralPath $EnvFile) {
        $text = [IO.File]::ReadAllText($EnvFile, $utf8NoBom)
        $nl = if ($text -match "`r`n") { "`r`n" } else { "`n" }
        $lines = [Collections.Generic.List[string]]($text -split '\r?\n')
        if ($lines.Count -gt 0 -and $lines[$lines.Count - 1] -eq '') { $lines.RemoveAt($lines.Count - 1) }
        $found = $false
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match '^\s*DEV_LAN_HOST\s*=') { $lines[$i] = $line; $found = $true }
        }
        if (-not $found) { $lines.Add($line) }
        [IO.File]::WriteAllText($EnvFile, (($lines -join $nl) + $nl), $utf8NoBom)
    } else {
        # No BOM: docker compose would read it as part of the first variable name.
        [IO.File]::WriteAllText($EnvFile, "$line`n", $utf8NoBom)
        [Console]::Error.WriteLine("Created $EnvFile; copy the rest from deploy/.env.example (MySQL passwords).")
    }
    [Console]::Error.WriteLine("Wrote $line to $EnvFile")
}
