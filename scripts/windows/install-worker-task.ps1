# Registers a Windows Task Scheduler task that runs the Anchorline watchdog (which runs the worker)
# when you log on, and restarts it if it ever stops. Runs as YOUR user; no admin rights needed.
#
# Run once, from the repo folder, in PowerShell:
#     powershell -ExecutionPolicy Bypass -File scripts\windows\install-worker-task.ps1
# Remove it later with:
#     Unregister-ScheduledTask -TaskName "Anchorline Worker" -Confirm:$false
#
# What it does NOT do: change power settings. The watchdog itself asks Windows not to sleep while it
# runs. Still: keep the laptop plugged in, lid open (or "do nothing" on lid close), and logged in.

$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
# python.exe -m (not anchorline.exe): Windows Smart App Control blocks the unsigned pip-generated launcher.
$exe = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $exe)) { throw "Not found: $exe. Create the venv and run 'pip install -e .[worker]' first." }
New-Item -ItemType Directory -Force (Join-Path $repo "var") | Out-Null
$log = Join-Path $repo "var\worker.log"

# cmd /c so stdout+stderr of the watchdog and worker are appended to var\worker.log
$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"`"$exe`" -m anchorline.cli supervise >> `"$log`" 2>&1`"" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName "Anchorline Worker" -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description "Anchorline paper-trading worker (watchdog + scheduler)" -Force | Out-Null
Write-Host "Registered 'Anchorline Worker'. Start it now with: Start-ScheduledTask -TaskName 'Anchorline Worker'"
Write-Host "Log file: $log"
