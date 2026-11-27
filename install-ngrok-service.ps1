# Installs ngrok as a Windows service for the Supertrend.py webhook tunnel.
# Run elevated. Starts at boot, restarts on failure, no window to close.
# Tunnel: https://gratified-outshoot-starter.ngrok-free.dev -> http://127.0.0.1:8786
$ErrorActionPreference = 'Stop'
$log = 'C:\Projects\AI-Trading\WTA-Oanda\install-ngrok-service.log'
Start-Transcript -Path $log -Force | Out-Null
try {
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) { throw 'Run this script as Administrator.' }

    $exe     = 'C:\Users\t_san\AppData\Local\Programs\ngrok\ngrok.exe'
    $userCfg = 'C:\Users\t_san\AppData\Local\ngrok\ngrok.yml'
    $svcDir  = 'C:\ProgramData\ngrok'
    $svcCfg  = Join-Path $svcDir 'ngrok.yml'

    # Authtoken from the user's config (never printed).
    $m = Select-String -Path $userCfg -Pattern '^\s*authtoken:\s*"?([^"\s]+)"?' | Select-Object -First 1
    if (-not $m) { throw "No authtoken found in $userCfg" }
    $token = $m.Matches[0].Groups[1].Value

    New-Item -ItemType Directory -Force -Path $svcDir | Out-Null
    $yml = @"
version: 3
agent:
  authtoken: $token
  log: C:\Projects\AI-Trading\WTA-Oanda\ngrok-service.log
  log_level: info
  log_format: logfmt
endpoints:
  - name: supertrend
    url: https://gratified-outshoot-starter.ngrok-free.dev
    upstream:
      url: http://127.0.0.1:8786
"@
    Set-Content -Path $svcCfg -Value $yml -Encoding ascii
    # Lock the file to SYSTEM + Administrators + t_san.
    icacls $svcCfg /inheritance:r /grant:r 'SYSTEM:F' 'Administrators:F' "$env:COMPUTERNAME\t_san:R" | Out-Null

    & $exe config check --config $svcCfg
    if ($LASTEXITCODE -ne 0) { throw 'config check failed' }

    # Remove an old service if present, stop any manually started ngrok (same domain can't be online twice).
    if (Get-Service ngrok -ErrorAction SilentlyContinue) {
        & $exe service stop 2>$null; & $exe service uninstall 2>$null
    }
    Get-Process ngrok -ErrorAction SilentlyContinue | Stop-Process -Force
    Start-Sleep 2

    & $exe service install --config $svcCfg
    if ($LASTEXITCODE -ne 0) { throw 'service install failed' }
    sc.exe config ngrok start= auto | Out-Null
    sc.exe failure ngrok reset= 86400 actions= restart/5000/restart/5000/restart/30000 | Out-Null
    & $exe service start
    Start-Sleep 6

    Get-Service ngrok | Format-Table Name, Status, StartType -AutoSize
    (Invoke-RestMethod http://127.0.0.1:4040/api/tunnels -TimeoutSec 5).tunnels | ForEach-Object { "$($_.public_url) -> $($_.config.addr)" }
    $r = Invoke-WebRequest https://gratified-outshoot-starter.ngrok-free.dev/healthz -UseBasicParsing -TimeoutSec 10 -Headers @{ 'ngrok-skip-browser-warning' = '1' }
    "public healthz: $($r.StatusCode) $($r.Content)"
    'DONE'
}
catch { "FAILED: $($_.Exception.Message)" }
finally { Stop-Transcript | Out-Null }
