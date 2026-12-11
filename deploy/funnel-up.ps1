<#
.SYNOPSIS
  Start the stack in Funnel mode: stable public https URL via Tailscale Funnel, APP_ENV=prod.

.DESCRIPTION
  Requires Tailscale installed and logged in on this PC, with HTTPS certificates and Funnel
  enabled for the tailnet (see README "고정 주소로 테스트하기 (Tailscale Funnel)").
  1. Reads this machine's MagicDNS name from `tailscale status --json` and writes
     DEV_TUNNEL_URL=https://<name> into deploy/.env (only that line).
  2. Brings up the stack with compose.funnel.yml (stops cloudflared first if tunnel mode ran).
  3. Runs `tailscale funnel --bg <port>`.
  4. Waits for /api/health on the public URL and prints the Kakao Redirect URI.

  The URL does not change between runs. SECURITY: reachable from the internet while it runs.
  Stop: tailscale funnel reset  (and compose down, command printed at the end).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File deploy\funnel-up.ps1 -ExternalDb
#>
[CmdletBinding()]
param(
    [switch]$ExternalDb,
    [string]$Project = 'ssal-tamp',
    [int]$TimeoutSec = 90
)
$ErrorActionPreference = 'Stop'
$deployDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = Split-Path -Parent $deployDir
$envFile = Join-Path $deployDir '.env'
$wasEnvFile = Join-Path $deployDir 'was.env'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$ts = (Get-Command tailscale -ErrorAction SilentlyContinue).Source
if (-not $ts) { $ts = 'C:\Program Files\Tailscale\tailscale.exe' }
if (-not (Test-Path $ts)) { throw 'Tailscale is not installed (winget install Tailscale.Tailscale), then log in.' }

# Parsed with regexes: ConvertFrom-Json in Windows PowerShell 5.1 chokes on this output
# (non-ASCII display names, keys that differ only by case). "Self" precedes "Peer".
$raw = (& $ts status --json | Out-String)
$state = if ($raw -match '"BackendState"\s*:\s*"([^"]+)"') { $Matches[1] } else { '' }
if ($state -ne 'Running') { throw "Tailscale is not running/logged in (state: $state). Run: tailscale up" }
$dns = if ($raw -match '"Self"[\s\S]*?"DNSName"\s*:\s*"([^"]+)"') { $Matches[1].TrimEnd('.') } else { '' }
if (-not $dns) { throw 'No MagicDNS name. Enable MagicDNS and HTTPS certificates in the Tailscale admin console (DNS tab).' }
$url = "https://$dns"

if (-not (Test-Path $wasEnvFile) -or -not (Select-String -Path $wasEnvFile -Pattern '^\s*SESSION_SECRET=.{32,}' -Quiet)) {
    throw 'deploy/was.env needs SESSION_SECRET (32+ chars) and the Kakao keys; run deploy\tunnel-up.ps1 once or add them.'
}

# Write only the DEV_TUNNEL_URL line.
$lines = @(); if (Test-Path $envFile) { $lines = @([IO.File]::ReadAllText($envFile, $utf8NoBom) -split '\r?\n') }
$out = New-Object System.Collections.Generic.List[string]; $done = $false
foreach ($l in $lines) {
    if ($l -match '^\s*#?\s*DEV_TUNNEL_URL\s*=') { if (-not $done) { $out.Add("DEV_TUNNEL_URL=$url"); $done = $true } }
    else { $out.Add($l) }
}
if (-not $done) { $out.Add("DEV_TUNNEL_URL=$url") }
[IO.File]::WriteAllText($envFile, (($out -join "`n").TrimEnd("`n") + "`n"), $utf8NoBom)

$files = @('-f', "$deployDir\docker-compose.yml", '-f', "$deployDir\compose.dev.yml")
$envs = @('--env-file', $envFile)
if ($ExternalDb) { $files += @('-f', "$repoRoot\DB\compose.external-db.yml"); $envs += @('--env-file', "$repoRoot\DB\.env") }
$files += @('-f', "$deployDir\compose.funnel.yml")
$compose = @('compose', '-p', $Project) + $files + $envs

# Tunnel mode leaves cloudflared behind; remove it so only Funnel exposes the app.
& docker @compose up -d --build --remove-orphans
if ($LASTEXITCODE) { throw 'docker compose up failed' }

$port = 8080
$m = Select-String -Path $envFile -Pattern '^\s*DEV_HTTP_PORT\s*=\s*(\d+)' | Select-Object -First 1
if ($m) { $port = [int]$m.Matches[0].Groups[1].Value }
# `funnel` blocks forever while waiting for the one-time "enable Funnel" approval in the browser,
# so run it with a timeout and show what it printed instead of hanging.
$outFile = [IO.Path]::GetTempFileName()
$p = Start-Process -FilePath $ts -ArgumentList @('funnel', '--bg', "$port") -NoNewWindow -PassThru -RedirectStandardOutput $outFile
if (-not $p.WaitForExit(40000)) { try { $p.Kill() } catch {} ; Write-Host (Get-Content $outFile -Raw); Remove-Item $outFile -ErrorAction SilentlyContinue; throw 'tailscale funnel did not finish: open the link above to enable Funnel for this tailnet, then rerun.' }
$p.WaitForExit(); $funnelOut = Get-Content $outFile -Raw; Remove-Item $outFile -ErrorAction SilentlyContinue
# ExitCode is often empty after Start-Process -PassThru; judge by the output instead.
if ($funnelOut -notmatch 'Funnel started|Available on the internet' -or $funnelOut -match 'is not enabled') { Write-Host $funnelOut; throw 'tailscale funnel failed (see above).' }

Write-Host "Waiting until $url answers /api/health..."
$deadline = (Get-Date).AddSeconds($TimeoutSec)
while ($true) {
    try { if ((Invoke-WebRequest "$url/api/health" -UseBasicParsing -TimeoutSec 8).StatusCode -eq 200) { break } } catch {}
    if ((Get-Date) -gt $deadline) { throw "$url did not answer in $TimeoutSec s" }
    Start-Sleep -Seconds 3
}
Write-Host ""
Write-Host "Public URL (STABLE, reachable from the INTERNET while Funnel is on): $url"
Write-Host "Kakao Login > Redirect URI : $url/api/auth/kakao/callback"
Write-Host "Unlink webhook URL         : $url/api/auth/kakao/unlink-webhook"
Write-Host "Stop: tailscale funnel reset ; docker $($compose -join ' ') down"
