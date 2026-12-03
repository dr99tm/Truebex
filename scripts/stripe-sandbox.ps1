<#
.SYNOPSIS
  The Stripe sandbox instance of the Truebex API: its own folder, settings, SQLite database and port,
  started by hand for tests and never by the production tasks. See docs/billing/stripe.md.

.EXAMPLE
  scripts\stripe-sandbox.ps1 -Action Init      # folder, storage and the non-secret .env lines
  scripts\stripe-sandbox.ps1 -Action Start -Tunnel   # API on 127.0.0.1:8011 + a cloudflared quick tunnel
  scripts\stripe-sandbox.ps1 -Action Restart   # the API only (after a secret is delivered); the tunnel and its address stay
  scripts\stripe-sandbox.ps1 -Action Status
  scripts\stripe-sandbox.ps1 -Action Stop

.NOTES
  Secrets (SECRET_KEY, STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET) reach the sandbox .env only through
  TruePass (`truepass deliver <name> --to dotenv:X:/truebex-api-sandbox/.env:<KEY>`); this script never
  reads or prints them. It refuses to start with a live Stripe key or the production database.
#>
param(
    [ValidateSet('Init', 'Start', 'Restart', 'Stop', 'Status')] [string] $Action = 'Status',
    [string] $Dir = 'X:\truebex-api-sandbox',
    [int] $Port = 8011,
    [switch] $Tunnel
)
$ErrorActionPreference = 'Stop'
$Server = Join-Path $PSScriptRoot '..\server' | Resolve-Path
$Python = Join-Path $Server '.venv\Scripts\python.exe'
$Cloudflared = Join-Path $env:USERPROFILE '.cloudflared\cloudflared.exe'
$EnvFile = Join-Path $Dir '.env'
$PidFile = Join-Path $Dir 'pids.json'
$Fwd = $Dir.Replace('\', '/')

function Get-EnvLines { if (Test-Path $EnvFile) { Get-Content $EnvFile } else { @() } }
function Test-EnvPrefix([string] $Key, [string[]] $Prefixes) {
    # True when KEY's value starts with one of the prefixes; the value itself is never returned.
    foreach ($line in Get-EnvLines) {
        if ($line -like "$Key=*") {
            $value = $line.Substring($Key.Length + 1)
            foreach ($p in $Prefixes) { if ($value.StartsWith($p)) { return $true } }
        }
    }
    return $false
}

function Test-EnvGuards {
    if (-not (Test-Path $EnvFile)) { throw "No ${EnvFile}: run -Action Init first" }
    if (Test-EnvPrefix 'STRIPE_SECRET_KEY' @('sk_live_', 'rk_live_')) { throw 'The sandbox .env holds a LIVE Stripe key: refused' }
    if (-not (Test-EnvPrefix 'STRIPE_SECRET_KEY' @('sk_test_', 'rk_test_'))) { Write-Warning 'STRIPE_SECRET_KEY is not a test key yet: /billing/plans will answer provider null' }
    if ((Get-EnvLines) -match 'truebex-api-data' -or (Get-EnvLines) -match 'Truebex[\\/]server[\\/]auth\.db') { throw 'The sandbox .env points at the production database: refused' }
}
function Start-Api {
    return Start-Process -FilePath $Python -WorkingDirectory $Dir -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $Dir 'api.log') -RedirectStandardError (Join-Path $Dir 'api.err.log') `
        -ArgumentList @('-m', 'uvicorn', 'app.main:app', '--app-dir', "$Server", '--host', '127.0.0.1', '--port', "$Port", '--proxy-headers')
}
function Wait-Listening([datetime] $Deadline) {
    while ((Get-Date) -lt $Deadline -and -not (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) { Start-Sleep -Seconds 2 }
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

switch ($Action) {
    'Init' {
        New-Item -ItemType Directory -Force (Join-Path $Dir 'storage') | Out-Null
        if (Test-Path $EnvFile) { Write-Output "$EnvFile exists: left as it is"; break }
        $lines = @(
            '# Truebex API, Stripe SANDBOX instance (scripts/stripe-sandbox.ps1). Test keys only.',
            "DATABASE_URL=sqlite:///$Fwd/sandbox.db",
            "STORAGE_DIR=$Fwd/storage",
            "SITE_URL=http://127.0.0.1:$Port",
            "API_URL=http://127.0.0.1:$Port",
            'CORS_ORIGINS=http://127.0.0.1:3000,http://localhost:3000',
            'BILLING_PROVIDER=stripe',
            'STRIPE_TAX_ENABLED=false',
            'HIDE_PRICES=false',
            'MAIL_BACKEND=console',
            'BACKGROUND_TASKS=inline',
            'SECRET_KEY=',
            'STRIPE_SECRET_KEY=',
            'STRIPE_WEBHOOK_SECRET='
        )
        Set-Content -Path $EnvFile -Value $lines -Encoding ascii
        Write-Output "Made $EnvFile. Deliver SECRET_KEY, STRIPE_SECRET_KEY and STRIPE_WEBHOOK_SECRET through TruePass."
    }
    'Start' {
        Test-EnvGuards
        if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { throw "Port $Port is taken" }
        $pids = @{}
        $api = Start-Api
        $pids.api = $api.Id
        if ($Tunnel) {
            # An empty --config keeps the quick tunnel off the production tunnel's config.yml.
            $empty = Join-Path $Dir 'cloudflared-empty.yml'
            Set-Content -Path $empty -Value '' -Encoding ascii
            $log = Join-Path $Dir 'tunnel.log'
            if (Test-Path $log) { Remove-Item $log }
            $tun = Start-Process -FilePath $Cloudflared -WindowStyle Hidden -PassThru -RedirectStandardError $log `
                -RedirectStandardOutput (Join-Path $Dir 'tunnel.out.log') `
                -ArgumentList @('tunnel', '--config', "$empty", '--no-autoupdate', '--url', "http://127.0.0.1:$Port")
            $pids.tunnel = $tun.Id
        }
        $pids | ConvertTo-Json | Set-Content -Path $PidFile -Encoding ascii
        $deadline = (Get-Date).AddSeconds(90)
        Write-Output "API pid $($api.Id) on http://127.0.0.1:$Port (listening: $(Wait-Listening $deadline))"
        if ($Tunnel) {
            $url = $null
            while ((Get-Date) -lt $deadline -and -not $url) {
                Start-Sleep -Seconds 2
                $m = Select-String -Path (Join-Path $Dir 'tunnel.log') -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' -ErrorAction SilentlyContinue | Select-Object -First 1
                if ($m) { $url = $m.Matches[0].Value }
            }
            Set-Content -Path (Join-Path $Dir 'tunnel-url.txt') -Value "$url" -Encoding ascii
            Write-Output "Tunnel pid $($pids.tunnel): $url  (webhook: $url/billing/webhooks/stripe)"
        }
    }
    'Restart' {
        # Picks up a newly delivered secret without stopping the tunnel, so the webhook URL stays valid.
        Test-EnvGuards
        if (-not (Test-Path $PidFile)) { throw 'Not started by this script: use -Action Start' }
        $pids = Get-Content $PidFile | ConvertFrom-Json
        if ($pids.api) { try { Stop-Process -Id $pids.api -Force -ErrorAction Stop } catch { Write-Output "api ($($pids.api)) was not running" } }
        $gone = (Get-Date).AddSeconds(20)
        while ((Get-Date) -lt $gone -and (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) { Start-Sleep -Seconds 1 }
        $api = Start-Api
        @{ api = $api.Id; tunnel = $pids.tunnel } | ConvertTo-Json | Set-Content -Path $PidFile -Encoding ascii
        Write-Output "API pid $($api.Id) on http://127.0.0.1:$Port (listening: $(Wait-Listening ((Get-Date).AddSeconds(90))))"
    }
    'Stop' {
        if (Test-Path $PidFile) {
            $pids = Get-Content $PidFile | ConvertFrom-Json
            foreach ($name in 'tunnel', 'api') {
                $id = $pids.$name
                if ($id) { try { Stop-Process -Id $id -Force -ErrorAction Stop; Write-Output "Stopped $name ($id)" } catch { Write-Output "$name ($id) was not running" } }
            }
            Remove-Item $PidFile
        }
        $left = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        if ($left) { Write-Warning "Port $Port is still held by pid $($left.OwningProcess)" }
    }
    'Status' {
        Write-Output "Folder       $Dir (.env: $(Test-Path $EnvFile))"
        Write-Output "Stripe key   test: $(Test-EnvPrefix 'STRIPE_SECRET_KEY' @('sk_test_', 'rk_test_'))  live: $(Test-EnvPrefix 'STRIPE_SECRET_KEY' @('sk_live_', 'rk_live_'))"
        Write-Output "Webhook key  set: $(Test-EnvPrefix 'STRIPE_WEBHOOK_SECRET' @('whsec_'))"
        Write-Output "Listening    $Port`: $([bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue))"
        $urlFile = Join-Path $Dir 'tunnel-url.txt'
        if (Test-Path $urlFile) { Write-Output "Tunnel       $(Get-Content $urlFile)" }
    }
}
