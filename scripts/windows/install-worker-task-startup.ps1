# Anchorline: run the worker at PC STARTUP, even when nobody is logged in (and also at logon).
# Replaces the logon-only task from install-worker-task.ps1. Run ONCE in an ADMINISTRATOR PowerShell:
#     powershell -ExecutionPolicy Bypass -File scripts\windows\install-worker-task-startup.ps1
#
# How: Task Scheduler "Run whether user is logged on or not" + "Do not store password" (S4U).
# No password is stored. The worker only needs internet access, which S4U tasks have.
# Also (while plugged in): never sleep, never hibernate, closing the lid does nothing.
# Undo: Unregister-ScheduledTask -TaskName "Anchorline Worker" -Confirm:$false

#Requires -RunAsAdministrator
$ErrorActionPreference = "Stop"
$TaskName = "Anchorline Worker"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$exe = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $exe)) { throw "Not found: $exe" }
New-Item -ItemType Directory -Force (Join-Path $repo "var") | Out-Null
$log = Join-Path $repo "var\worker.log"
$user = "$env:USERDOMAIN\$env:USERNAME"

# 1. Stop the current worker (a few seconds; the next one resumes from the database).
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
}
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match 'anchorline\.cli (worker|supervise)' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 3

# 2. Register: starts at boot (no login needed) and at logon; restarts every minute if it stops.
$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"`"$exe`" -m anchorline.cli supervise >> `"$log`" 2>&1`"" -WorkingDirectory $repo
$triggers = @((New-ScheduledTaskTrigger -AtStartup), (New-ScheduledTaskTrigger -AtLogOn -User $user))
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType S4U -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Settings $settings `
    -Principal $principal -Description "Anchorline paper-trading worker (watchdog + scheduler); runs at startup" -Force | Out-Null

# 3. Power (plugged in only): no sleep, no hibernate, lid close does nothing.
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0
powercfg /setactive SCHEME_CURRENT

# 4. Start it now and show the result.
Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 15
$t = Get-ScheduledTask -TaskName $TaskName
Write-Host ""
Write-Host "Task: $($t.TaskName)  State: $($t.State)  Logon: $($t.Principal.LogonType)  Triggers: $(($t.Triggers | ForEach-Object { $_.CimClass.CimClassName -replace 'MSFT_Task','' -replace 'Trigger','' }) -join ', ')"
Write-Host "Done. You can close this window."
