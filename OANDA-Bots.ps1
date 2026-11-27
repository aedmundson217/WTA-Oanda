<#
OANDA-Bots.ps1 - run the 12 OANDA practice bots in the background, with no windows.

  OANDA-Bots.ps1 start [bot ...]   start every bot (or the ones named) that is not already running
  OANDA-Bots.ps1 stop  [bot ...]   stop them the way Ctrl-C does ("Stopped by user" in the log)
  OANDA-Bots.ps1 status            which bots are running, and since when

Double-click Start-OANDA-Bots.bat / Stop-OANDA-Bots.bat / Status-OANDA-Bots.bat for the same thing.

Each bot runs its own .bat (venv + script) in a hidden console created through WMI, so it belongs
to no app, terminal or window: closing Claude, a terminal tab or this window cannot stop it.
A bot's own log is unchanged (WTA-Oanda\<bot>-YYYY-MM-DD.log). Anything it prints to the console,
including a crash before its log opens, is appended to WTA-Oanda\console_logs\<bot>.log.
Only these 12 OANDA bots are touched - never the IBKR bots, the dashboards or ngrok.
#>
param(
    [Parameter(Position = 0)][ValidateSet('start', 'stop', 'status')][string]$Action = 'status',
    [Parameter(Position = 1, ValueFromRemainingArguments = $true)][string[]]$Only
)
$ErrorActionPreference = 'Stop'
$Dir = 'C:\Projects\AI-Trading\WTA-Oanda'
$ConsoleLogs = Join-Path $Dir 'console_logs'

# name = the .py / .bat name; args = how it is normally run
$Bots = [ordered]@{
    'WTA-Bot-OANDA'   = '--anytime'
    'WTA-Bot-OANDAv2' = ''
    'WTA-Bot-OANDAv3' = ''
    'WTA-Bot-OANDAv4' = ''
    'Supertrend'      = ''
    'MDS-Supertrend'  = ''
    'SuperTrendv2'    = ''
    'PATrendTracer'   = '--anytime'
    'PATrendTracerv2' = '--anytime'
    'PATrendTracerv3' = '--anytime'
    'ORB_Bot'         = '--anytime'
    'ORB_Botv2'       = ''
}

function Select-Bots {
    if (-not $Only) { return @($Bots.Keys) }
    foreach ($n in $Only) {
        if (-not $Bots.Contains($n)) { throw "Unknown bot '$n'. Known: $($Bots.Keys -join ', ')" }
    }
    return $Only
}

function Get-BotProcs([string]$name) {
    # "\Supertrend.py" never matches MDS-Supertrend.py or SuperTrendv2.py (different text before ".py")
    $pat = [regex]::Escape("WTA-Oanda\$name.py")
    @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -match $pat })
}

function Start-Bot([string]$name) {
    $running = Get-BotProcs $name
    if ($running.Count) {
        "{0,-16} already running (since {1:MM-dd HH:mm}) - not started again" -f $name, $running[0].CreationDate
        return
    }
    $bat = Join-Path $Dir "$name.bat"
    if (-not (Test-Path $bat)) { "{0,-16} MISSING {1}" -f $name, $bat; return }
    New-Item -ItemType Directory -Force $ConsoleLogs | Out-Null
    $log = Join-Path $ConsoleLogs "$name.log"
    Add-Content -Path $log -Value ("`r`n===== started {0:yyyy-MM-dd HH:mm:ss} =====" -f (Get-Date))
    $cmd = 'cmd.exe /c ""{0}" {1} >> "{2}" 2>&1"' -f $bat, $Bots[$name], $log
    $startup = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0 }
    $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
        CommandLine = $cmd; CurrentDirectory = $Dir; ProcessStartupInformation = $startup }
    if ($r.ReturnValue -eq 0) { "{0,-16} started hidden {1}" -f $name, $Bots[$name] }
    else { "{0,-16} FAILED to start (WMI code {1})" -f $name, $r.ReturnValue }
}

function Stop-Bot([string]$name) {
    $procs = Get-BotProcs $name
    if (-not $procs.Count) { "{0,-16} not running" -f $name; return }
    $pids = $procs.ProcessId
    # the cmd.exe that runs the .bat (it would sit at "Terminate batch job (Y/N)?" after Ctrl-C)
    $parents = @($procs | ForEach-Object { Get-CimInstance Win32_Process -Filter "ProcessId=$($_.ParentProcessId)" } |
        Where-Object { $_ -and $_.Name -eq 'cmd.exe' -and $pids -notcontains $_.ProcessId })
    # Ctrl-C from a separate process (OANDA-Bots-CtrlC.ps1), so this window keeps its own console
    $null = powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File (Join-Path $Dir 'OANDA-Bots-CtrlC.ps1') $pids[0]
    $deadline = (Get-Date).AddSeconds(20)
    while ((Get-BotProcs $name).Count -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
    $left = Get-BotProcs $name
    $how = 'stopped (Ctrl-C)'
    if ($left.Count) {
        $left | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        $how = 'did not stop on Ctrl-C within 20 s - FORCE-stopped'
    }
    $parents | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    "{0,-16} {1}" -f $name, $how
}

function Show-Status {
    foreach ($name in $Bots.Keys) {
        $p = Get-BotProcs $name
        if ($p.Count) { "{0,-16} RUNNING since {1:MM-dd HH:mm}" -f $name, ($p | Sort-Object CreationDate)[0].CreationDate }
        else { "{0,-16} -- not running" -f $name }
    }
}

switch ($Action) {
    'start' { foreach ($n in Select-Bots) { Start-Bot $n } }
    'stop' { foreach ($n in Select-Bots) { Stop-Bot $n } }
    'status' { Show-Status }
}
