<#
  Start MAX automatically when you log in (runs hidden in your user session so it can use
  the mic, speakers and control apps). Remove with -Remove.

      powershell -ExecutionPolicy Bypass -File setup\autostart.ps1
      powershell -ExecutionPolicy Bypass -File setup\autostart.ps1 -Remove
#>
param([switch]$Remove)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Task = "MAX Assistant"

if ($Remove) {
  Unregister-ScheduledTask -TaskName $Task -Confirm:$false -ErrorAction SilentlyContinue
  Write-Host "Autostart removed."
  exit 0
}

$pyw = Join-Path $Root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pyw)) { throw "Run setup\install.ps1 first (.venv missing)." }
# pythonw = no console window. Logs go to <data>\logs\max.log.
$action = New-ScheduledTaskAction -Execute $pyw -Argument "-m core.cli serve --quiet" -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$trigger.Delay = "PT20S"  # give Ollama / audio devices a moment after logon
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $Task -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Write-Host "MAX will start at logon. Start it now with:  Start-ScheduledTask -TaskName '$Task'"
