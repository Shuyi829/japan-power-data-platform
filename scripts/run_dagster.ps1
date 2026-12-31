# Start Dagster for this project: web UI (http://127.0.0.1:3000) + scheduler daemon.
# Schedules come from config/sources.yaml and start running as soon as this is up.
# Used by the Windows scheduled task (scripts/register_dagster_task.ps1), or run by hand:
#   powershell -ExecutionPolicy Bypass -File scripts\run_dagster.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:DAGSTER_HOME = Join-Path $root ".dagster_home"
$env:PYTHONUTF8 = "1"

$uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $uv) { $uv = Join-Path $env:USERPROFILE ".local\bin\uv.exe" }  # default uv install path

$logDir = Join-Path $env:DAGSTER_HOME "logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir ("dagster_{0:yyyyMMdd_HHmmss}.log" -f (Get-Date))

& $uv run dagster dev -h 127.0.0.1 -p 3000 *>> $log
