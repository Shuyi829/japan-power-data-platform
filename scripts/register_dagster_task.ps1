# Register a Windows scheduled task that starts Dagster (scripts/run_dagster.ps1) when you
# log on, hidden, and restarts it if it crashes. Run once in PowerShell:
#   powershell -ExecutionPolicy Bypass -File scripts\register_dagster_task.ps1
# Remove it again with:
#   Unregister-ScheduledTask -TaskName "jpower-dagster" -Confirm:$false
$ErrorActionPreference = "Stop"
$script = Join-Path $PSScriptRoot "run_dagster.ps1"

$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName "jpower-dagster" -Action $action -Trigger $trigger `
    -Settings $settings -Description "Japan power data platform: Dagster UI + schedules" -Force
Start-ScheduledTask -TaskName "jpower-dagster"
Write-Host "Registered and started. UI: http://127.0.0.1:3000 (give it ~30 s to come up)"
