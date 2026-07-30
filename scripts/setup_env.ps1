# MAX Environment & Dependencies Setup Script
Write-Host "=================================================" -ForegroundColor Cyan
Write-Host "  MAX AI Assistant Operating System Environment  " -ForegroundColor Cyan
Write-Host "=================================================" -ForegroundColor Cyan

# Check Python 3.10+
Write-Host "[1/4] Checking Python environment..." -ForegroundColor Yellow
python --version

# Install AI Engine & Speech Engine dependencies
Write-Host "[2/4] Installing Python AI & Speech Engine dependencies..." -ForegroundColor Yellow
pip install -r d:\MAX\src\ai_engine\requirements.txt --quiet
pip install -r d:\MAX\src\speech\requirements.txt --quiet

# Check Java 21 & Maven
Write-Host "[3/4] Checking Java 21 & Maven..." -ForegroundColor Yellow
java -version
mvn -version

# Check .NET 9 SDK
Write-Host "[4/4] Checking .NET 9 SDK..." -ForegroundColor Yellow
dotnet --version

Write-Host "MAX Environment Setup Complete!" -ForegroundColor Green
