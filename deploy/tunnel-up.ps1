<#
.SYNOPSIS
  Start the stack in tunnel mode (Cloudflare quick tunnel): public https URL, APP_ENV=prod.

.DESCRIPTION
  1. Makes sure deploy/was.env has a SESSION_SECRET (generates one with a CSPRNG and writes
     only that line if it is missing; the value is never printed) and checks that the Kakao
     keys prod requires are present (values are never printed).
  2. Starts the cloudflared service first, waits for its https://*.trycloudflare.com URL in
     the logs, and writes DEV_TUNNEL_URL=<url> into deploy/.env (only that line).
  3. Brings up the rest of the stack, so PUBLIC_BASE_URL / KAKAO_REDIRECT_URI use the URL.
  4. Prints the Kakao Redirect URI and webhook URL to register (they change on every new
     quick tunnel) and the command to stop.

  A running cloudflared is reused (same URL). -NewUrl recreates it for a fresh URL.

  SECURITY: while it runs, the stack is reachable from the internet.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File deploy\tunnel-up.ps1 -ExternalDb
#>
[CmdletBinding()]
param(
    # Use the separately managed MySQL (DB/docker-compose.yml + DB/compose.external-db.yml).
    [switch]$ExternalDb,
    # Recreate cloudflared to get a new quick-tunnel URL.
    [switch]$NewUrl,
    [string]$Project = 'ssal-tamp',
    [int]$TimeoutSec = 90
)
$ErrorActionPreference = 'Stop'

$deployDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = Split-Path -Parent $deployDir
$envFile = Join-Path $deployDir '.env'
$wasEnvFile = Join-Path $deployDir 'was.env'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Read-EnvLines([string]$path) {
    if (-not (Test-Path -LiteralPath $path)) { return @() }
    $text = [IO.File]::ReadAllText($path, $utf8NoBom)
    return @($text -split '\r?\n')
}

function Get-EnvValue([string]$path, [string]$name) {
    foreach ($l in (Read-EnvLines $path)) {
        if ($l -match "^\s*$name\s*=(.*)$") { return $Matches[1].Trim().Trim('"').Trim("'") }
    }
    return ''
}

# Replace the NAME= line (or append it); every other line is kept as is. No BOM.
function Set-EnvLine([string]$path, [string]$name, [string]$value) {
    $line = "$name=$value"
    if (Test-Path -LiteralPath $path) {
        $text = [IO.File]::ReadAllText($path, $utf8NoBom)
        $nl = if ($text -match "`r`n") { "`r`n" } else { "`n" }
        $lines = [Collections.Generic.List[string]]($text -split '\r?\n')
        if ($lines.Count -gt 0 -and $lines[$lines.Count - 1] -eq '') { $lines.RemoveAt($lines.Count - 1) }
        $found = $false
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match "^\s*$name\s*=") { $lines[$i] = $line; $found = $true }
        }
        if (-not $found) { $lines.Add($line) }
        [IO.File]::WriteAllText($path, (($lines -join $nl) + $nl), $utf8NoBom)
    } else {
        [IO.File]::WriteAllText($path, "$line`n", $utf8NoBom)
    }
}

function New-Secret {
    $bytes = New-Object byte[] 48
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function Invoke-Compose {
    # Native stderr (compose progress) must not become a terminating error in PS 5.1.
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { & docker compose @composeArgs @args } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { throw "docker compose $($args -join ' ') failed (exit $LASTEXITCODE)" }
}

# ---- preflight --------------------------------------------------------------------------
if (-not (Test-Path -LiteralPath $envFile)) {
    throw "deploy/.env not found. Copy deploy/.env.example to deploy/.env first."
}
if ($env:DEV_TUNNEL_URL) {
    throw 'DEV_TUNNEL_URL is set in this shell and would override deploy/.env; remove it first.'
}

$secret = Get-EnvValue $wasEnvFile 'SESSION_SECRET'
if (-not $secret) {
    Set-EnvLine $wasEnvFile 'SESSION_SECRET' (New-Secret)
    Write-Host 'Generated SESSION_SECRET in deploy/was.env (value not shown).'
} elseif ($secret.Length -lt 32) {
    throw 'SESSION_SECRET in deploy/was.env is shorter than 32 characters; prod (tunnel mode) refuses it.'
}
$missing = @('KAKAO_REST_API_KEY', 'KAKAO_CLIENT_SECRET') | Where-Object { -not (Get-EnvValue $wasEnvFile $_) }
if ($missing) {
    throw ("Tunnel mode runs APP_ENV=prod, which requires {0} in deploy/was.env " -f ($missing -join ', ')) +
          '(Kakao Developers > App Keys / Kakao Login > Security). Dev login is not available in this mode.'
}
if (-not (Get-EnvValue $wasEnvFile 'KAKAO_ADMIN_KEY')) {
    Write-Warning 'KAKAO_ADMIN_KEY is empty: withdrawal will not call Kakao unlink and the unlink webhook will answer 401.'
}

$script:composeArgs = @('-p', $Project,
    '-f', (Join-Path $deployDir 'docker-compose.yml'),
    '-f', (Join-Path $deployDir 'compose.dev.yml'))
if ($ExternalDb) { $script:composeArgs += @('-f', (Join-Path $repoRoot 'DB\compose.external-db.yml')) }
$script:composeArgs += @('-f', (Join-Path $deployDir 'compose.tunnel.yml'), '--env-file', $envFile)
if ($ExternalDb) { $script:composeArgs += @('--env-file', (Join-Path $repoRoot 'DB\.env')) }

# ---- 1. cloudflared first ---------------------------------------------------------------
# DEV_TUNNEL_URL is not known yet; a placeholder satisfies interpolation for this step only
# (cloudflared's own config does not use it, so the later `up` does not recreate it).
$env:DEV_TUNNEL_URL = 'https://pending.invalid'
try {
    $upArgs = @('up', '-d')
    if ($NewUrl) { $upArgs += '--force-recreate' }
    Invoke-Compose @upArgs 'cloudflared'
    $cid = (Invoke-Compose 'ps' '-q' 'cloudflared' | Select-Object -First 1)
} finally {
    Remove-Item Env:DEV_TUNNEL_URL -ErrorAction SilentlyContinue
}
if (-not $cid) { throw 'cloudflared container is not running.' }

Write-Host 'Waiting for the quick-tunnel URL...'
$url = $null
$deadline = (Get-Date).AddSeconds($TimeoutSec)
while (-not $url -and (Get-Date) -lt $deadline) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    $logs = (& docker logs $cid 2>&1 | ForEach-Object { "$_" }) -join "`n"
    $ErrorActionPreference = $old
    $found = [regex]::Matches($logs, 'https://[a-z0-9-]+\.trycloudflare\.com')
    if ($found.Count -gt 0) { $url = $found[$found.Count - 1].Value } else { Start-Sleep -Seconds 2 }
}
if (-not $url) { throw "No trycloudflare.com URL in cloudflared logs after $TimeoutSec s (docker logs $cid)." }

Set-EnvLine $envFile 'DEV_TUNNEL_URL' $url
Write-Host "Wrote DEV_TUNNEL_URL=$url to deploy/.env"

# ---- 2. the rest of the stack -----------------------------------------------------------
Invoke-Compose 'up' '-d' '--build'

# A brand-new trycloudflare.com name can take a minute to resolve (negative DNS caching).
Write-Host 'Waiting until the public URL answers /api/health...'
$ready = $false
$deadline = (Get-Date).AddSeconds(120)
while (-not $ready -and (Get-Date) -lt $deadline) {
    try {
        $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 10 -Uri "$url/api/health"
        $ready = ($r.StatusCode -eq 200)
    } catch { Start-Sleep -Seconds 5 }
}
if (-not $ready) { Write-Warning "$url is not answering yet (DNS can lag); try again in a minute." }

$stop = "docker compose " + (($script:composeArgs | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }) -join ' ') + ' down'
Write-Host ''
Write-Host "Public URL (reachable from the INTERNET while this runs): $url"
Write-Host ''
Write-Host 'Kakao console (developers.kakao.com) - this URL changes on every new quick tunnel:'
Write-Host "  Kakao Login > Redirect URI : $url/api/auth/kakao/callback"
Write-Host "  Unlink webhook URL         : $url/api/auth/kakao/unlink-webhook"
Write-Host ''
Write-Host 'Stop (removes the public URL; keeps the database):'
Write-Host "  $stop"
