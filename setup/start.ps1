<#
  Start everything MAX needs, in one go: Ollama (brain), ComfyUI (images) and MAX itself.

      powershell -ExecutionPolicy Bypass -File setup\start.ps1                 # images engine per config (auto)
      powershell -ExecutionPolicy Bypass -File setup\start.ps1 -Images keep    # ComfyUI up the whole time
      powershell -ExecutionPolicy Bypass -File setup\start.ps1 -Images ondemand
      powershell -ExecutionPolicy Bypass -File setup\start.ps1 -Hidden         # no console (logs in D:\MAX\logs)

  -Images keep     ComfyUI starts with MAX and stays running: the image model stays cached in RAM, so
                   every image is a "warm" one. Costs ~1.5 GB RAM and a few hundred MB of VRAM.
  -Images ondemand ComfyUI starts on the first image and stops after images.idle_shutdown_min.
                   Best on 4 GB GPUs, where every MB of VRAM helps the brain answer quickly.
  auto (default)   keep on GPUs >= 6 GB, ondemand below.
#>
param(
  [ValidateSet("auto", "keep", "ondemand")][string]$Images = "",
  [switch]$NoMic,
  [switch]$Hidden
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$max = Join-Path $Root ".venv\Scripts\max.exe"
if (-not (Test-Path $max)) { throw "Run setup\install.ps1 first (.venv missing)." }

# 1. Ollama
$ollamaUp = $false
try { Invoke-RestMethod "http://127.0.0.1:11434/api/tags" -TimeoutSec 2 | Out-Null; $ollamaUp = $true } catch {}
if (-not $ollamaUp) {
  $app = "$env:LOCALAPPDATA\Programs\Ollama\ollama app.exe"
  if (Test-Path $app) { Start-Process $app } else { Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden }
  for ($i = 0; $i -lt 30 -and -not $ollamaUp; $i++) {
    Start-Sleep 1
    try { Invoke-RestMethod "http://127.0.0.1:11434/api/tags" -TimeoutSec 2 | Out-Null; $ollamaUp = $true } catch {}
  }
  if ($ollamaUp) { Write-Host "Ollama started" -ForegroundColor Green } else { Write-Host "Ollama didn't start - MAX will keep retrying" -ForegroundColor Yellow }
}

# 2 + 3. MAX (starts and supervises ComfyUI itself, so it can free VRAM for the brain when needed)
$argsMax = @("serve")
if ($Images) { $argsMax += @("--images-engine", $Images) }
if ($NoMic) { $argsMax += "--no-mic" }
if ($Hidden) {
  $pyw = Join-Path $Root ".venv\Scripts\pythonw.exe"
  Start-Process $pyw -ArgumentList (@("-m", "core.cli") + $argsMax + "--quiet") -WorkingDirectory $Root -WindowStyle Hidden
  Write-Host "MAX started in the background. Logs: D:\MAX\logs\max.log"
} else {
  & $max @argsMax
}
