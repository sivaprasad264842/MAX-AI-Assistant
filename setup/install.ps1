<#
  MAX installer for Windows. Safe to re-run: every step checks before it acts.

  Usage (from the project folder, in PowerShell):
      powershell -ExecutionPolicy Bypass -File setup\install.ps1
      powershell -ExecutionPolicy Bypass -File setup\install.ps1 -DataDir E:\MAX -SkipImages
      powershell -ExecutionPolicy Bypass -File setup\install.ps1 -ImageModels flux2-klein-4b   # extra image models

  What it does
    1. Python 3.12 virtual environment + MAX packages
    2. Ollama (if missing) with its model folder on the data drive
    3. ComfyUI + CUDA PyTorch in its own venv (image generation) + the ComfyUI-GGUF node
       (quantized FLUX.2 / Z-Image / Qwen-Image models)
    4. Tailscale (private network for phone / iPad)
    5. Downloads the models that fit this machine (setup\download_models.py)
    6. Runs `max doctor`
#>
param(
  [string]$DataDir = "D:\MAX",
  [switch]$SkipImages,
  [switch]$SkipTailscale,
  [switch]$SkipModels,
  [string[]]$ImageModels = @()
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Ok($msg) { Write-Host "    $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "    $msg" -ForegroundColor Yellow }
function Have($cmd) { return [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function Winget($id) {
  if (-not (Have winget)) { throw "winget is missing. Install 'App Installer' from the Microsoft Store." }
  winget install --id $id -e --accept-package-agreements --accept-source-agreements --silent
}

# ---- 0. data folder -------------------------------------------------------
Step "Data folder: $DataDir"
New-Item -ItemType Directory -Force "$DataDir\models\ollama", "$DataDir\data", "$DataDir\logs", "$DataDir\media" | Out-Null
$cfgText = Get-Content "$Root\config.yaml" -Raw
$fwd = $DataDir -replace '\\', '/'
if ($cfgText -notmatch [regex]::Escape("data: $fwd")) {
  $cfgText = $cfgText -replace '(?m)^(\s*data:\s*)\S+', "`${1}$fwd"
  $cfgText = $cfgText -replace '(?m)^(\s*comfyui:\s*)\S+', "`${1}$fwd/ComfyUI"
  [IO.File]::WriteAllText("$Root\config.yaml", $cfgText, (New-Object Text.UTF8Encoding $false))
  Ok "config.yaml paths updated"
}

# ---- 1. Python ------------------------------------------------------------
Step "Python 3.12 environment"
$py = $null
try { $py = (& py -3.12 -c "import sys;print(sys.executable)") 2>$null } catch {}
if (-not $py) {
  Warn "Python 3.12 not found - installing"
  Winget "Python.Python.3.12"
  $py = (& py -3.12 -c "import sys;print(sys.executable)")
}
if (-not (Test-Path "$Root\.venv\Scripts\python.exe")) { & $py -m venv "$Root\.venv" }
& "$Root\.venv\Scripts\python.exe" -m pip install --upgrade pip -q
& "$Root\.venv\Scripts\python.exe" -m pip install -e "$Root[dev]" -q
Ok "MAX packages installed"
if (-not (Test-Path "$Root\.env")) { Copy-Item "$Root\.env.example" "$Root\.env"; Ok ".env created (add free API keys later if you want ONLINE mode)" }
New-Item -ItemType Directory -Force "$Root\scripts" | Out-Null

# ---- 2. Ollama ------------------------------------------------------------
Step "Ollama"
$ollamaModels = "$DataDir\models\ollama"
if ([Environment]::GetEnvironmentVariable("OLLAMA_MODELS", "User") -ne $ollamaModels) {
  [Environment]::SetEnvironmentVariable("OLLAMA_MODELS", $ollamaModels, "User")
  [Environment]::SetEnvironmentVariable("OLLAMA_FLASH_ATTENTION", "1", "User")
  [Environment]::SetEnvironmentVariable("OLLAMA_KV_CACHE_TYPE", "q8_0", "User")
  $restartOllama = $true
  Ok "Ollama will store models in $ollamaModels"
}
$env:OLLAMA_MODELS = $ollamaModels; $env:OLLAMA_FLASH_ATTENTION = "1"; $env:OLLAMA_KV_CACHE_TYPE = "q8_0"
if (-not (Have ollama)) { Winget "Ollama.Ollama"; $restartOllama = $true }
if ($restartOllama) {
  Get-Process "ollama app", "ollama" -ErrorAction SilentlyContinue | Stop-Process -Force
  Start-Sleep 2
  $app = "$env:LOCALAPPDATA\Programs\Ollama\ollama app.exe"
  if (Test-Path $app) { Start-Process $app } else { Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden }
  Start-Sleep 5
}
Ok "Ollama ready"

# ---- 3. ComfyUI -----------------------------------------------------------
if (-not $SkipImages) {
  Step "ComfyUI (image generation)"
  $comfy = "$DataDir\ComfyUI"
  if (-not (Test-Path "$comfy\main.py")) {
    if (-not (Have git)) { Winget "Git.Git"; $env:PATH += ";C:\Program Files\Git\cmd" }
    git clone --depth 1 https://github.com/comfyanonymous/ComfyUI.git $comfy
  }
  if (-not (Test-Path "$comfy\.venv\Scripts\python.exe")) { & $py -m venv "$comfy\.venv" }
  $cpy = "$comfy\.venv\Scripts\python.exe"
  & $cpy -m pip install --upgrade pip -q
  $hasTorch = (& $cpy -c "import torch;print(torch.cuda.is_available())" 2>$null)
  if ($hasTorch -ne "True") {
    & $cpy -m pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128 -q
  }
  & $cpy -m pip install -r "$comfy\requirements.txt" -q
  Ok "ComfyUI installed (MAX starts it on demand)"
  # GGUF loader for quantized models (city96/ComfyUI-GGUF, Apache-2.0)
  $gguf = "$comfy\custom_nodes\ComfyUI-GGUF"
  if (-not (Test-Path "$gguf\nodes.py")) {
    if (-not (Have git)) { Winget "Git.Git"; $env:PATH += ";C:\Program Files\Git\cmd" }
    git clone --depth 1 https://github.com/city96/ComfyUI-GGUF.git $gguf
  }
  & $cpy -m pip install -r "$gguf\requirements.txt" -q
  Ok "ComfyUI-GGUF node installed"
}

# ---- 4. Tailscale ---------------------------------------------------------
if (-not $SkipTailscale) {
  Step "Tailscale (private network for phone / iPad)"
  if (-not (Test-Path "C:\Program Files\Tailscale\tailscale.exe")) { Winget "tailscale.tailscale" }
  Ok "Installed. Log in from the Tailscale tray icon, then see docs\SETUP.md 'Phone and iPad'."
}

# ---- 5. models ------------------------------------------------------------
if (-not $SkipModels) {
  Step "Models for this machine"
  $args5 = @("$Root\setup\download_models.py")
  if ($SkipImages) { $args5 += "--skip-images" }
  & "$Root\.venv\Scripts\python.exe" @args5
  if ($ImageModels.Count -gt 0 -and -not $SkipImages) {
    $dl = @("download", "--images")
    foreach ($m in $ImageModels) { $dl += @("--model", $m) }
    & "$Root\.venv\Scripts\max.exe" @dl
  }
}

# ---- 6. doctor ------------------------------------------------------------
Step "Checking everything"
& "$Root\.venv\Scripts\max.exe" doctor
Write-Host "`nNext:  .venv\Scripts\max serve      (or setup\autostart.ps1 to start MAX at logon)" -ForegroundColor Cyan
